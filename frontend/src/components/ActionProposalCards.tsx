import React, { useState } from 'react';
import axios from 'axios';
import {
  CheckCircle2,
  Plus,
  RefreshCw,
  AlertTriangle,
  Layers,
  ArrowRightLeft,
  TrendingUp,
  TrendingDown,
  Sparkles,
} from 'lucide-react';

export type PaperAccountMode = 'SHORT_TERM' | 'MID_TERM' | 'LONG_TERM' | 'ETF_DCA';

export interface PaperPlanProposalItem {
  symbol: string;
  name?: string;
  account_mode: PaperAccountMode | string;
  strategy_id?: string;
  stop_loss_price?: number | null;
  target_price?: number | null;
  per_installment_amount?: number | null;
  base_tranches?: number | null;
  dca_interval_days?: number | null;
  total_budget?: number | null;
  reason?: string;
}

export interface PaperPlanProposal {
  title?: string;
  items: PaperPlanProposalItem[];
}

export interface MirrorTradeProposalItem {
  symbol: string;
  name?: string;
  action: 'BUY' | 'SELL' | string;
  price: number;
  shares: number;
  account_mode?: string;
  reason?: string;
}

export interface MirrorTradeProposal {
  title?: string;
  items: MirrorTradeProposalItem[];
}

export interface ExtractedActionProposals {
  cleanContent: string;
  paperProposals: PaperPlanProposal[];
  mirrorProposals: MirrorTradeProposal[];
}

const MODE_META: Record<
  string,
  { badge: string; shortLabel: string; badgeClass: string }
> = {
  SHORT_TERM: {
    badge: '⚡短线',
    shortLabel: '短线',
    badgeClass: 'bg-rose-950/90 text-rose-300 border-rose-700/60',
  },
  MID_TERM: {
    badge: '📈中线',
    shortLabel: '中线',
    badgeClass: 'bg-blue-950/90 text-blue-300 border-blue-700/60',
  },
  LONG_TERM: {
    badge: '🏛️长线',
    shortLabel: '长线',
    badgeClass: 'bg-emerald-950/90 text-emerald-300 border-emerald-700/60',
  },
  ETF_DCA: {
    badge: '🛡️ETF定投',
    shortLabel: 'ETF定投',
    badgeClass: 'bg-cyan-950/90 text-cyan-300 border-cyan-700/60',
  },
};

function normalizeAccountMode(raw?: string): PaperAccountMode {
  const val = String(raw || '').trim().toUpperCase();
  if (val === 'SHORT_TERM' || val === 'SHORT') return 'SHORT_TERM';
  if (val === 'LONG_TERM' || val === 'LONG') return 'LONG_TERM';
  if (val === 'ETF_DCA' || val === 'ETF' || val === 'DCA') return 'ETF_DCA';
  return 'MID_TERM';
}

function getModeMeta(raw?: string) {
  const normalized = normalizeAccountMode(raw);
  return MODE_META[normalized] || MODE_META.MID_TERM;
}

function safeParseJsonObject(raw: string): any | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    return JSON.parse(trimmed);
  } catch {
    try {
      const startObj = trimmed.indexOf('{');
      const endObj = trimmed.lastIndexOf('}');
      if (startObj !== -1 && endObj > startObj) {
        return JSON.parse(trimmed.slice(startObj, endObj + 1));
      }
      const startArr = trimmed.indexOf('[');
      const endArr = trimmed.lastIndexOf(']');
      if (startArr !== -1 && endArr > startArr) {
        return JSON.parse(trimmed.slice(startArr, endArr + 1));
      }
    } catch {
      return null;
    }
  }
  return null;
}

function formatAxiosError(err: any, fallback: string): string {
  const detail = err?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((d: any) => (typeof d === 'string' ? d : d?.msg || JSON.stringify(d)))
      .join('; ');
  }
  if (typeof err?.response?.data?.message === 'string' && err.response.data.message.trim()) {
    return err.response.data.message;
  }
  return err?.message || fallback;
}

/**
 * Safely extracts complete ```paper_plan_proposal``` and ```mirror_trade_proposal```
 * fenced blocks from markdown content. Incomplete/unclosed streaming blocks or malformed
 * JSON are ignored gracefully without throwing.
 * Leaves ```condition_proposal``` untouched so AIConditionCard renders as before.
 */
export function extractActionProposals(content: string): ExtractedActionProposals {
  if (!content || typeof content !== 'string') {
    return { cleanContent: content || '', paperProposals: [], mirrorProposals: [] };
  }

  const paperProposals: PaperPlanProposal[] = [];
  const mirrorProposals: MirrorTradeProposal[] = [];

  const blockRegex = /```(paper_plan_proposal|mirror_trade_proposal)[ \t]*\r?\n([\s\S]*?)```/gi;

  const cleanContent = content
    .replace(blockRegex, (fullMatch, rawTag: string, rawBody: string) => {
      const tag = String(rawTag || '').toLowerCase();
      const parsed = safeParseJsonObject(rawBody);
      if (!parsed) {
        return fullMatch;
      }

      if (tag === 'paper_plan_proposal') {
        const rawItems = Array.isArray(parsed)
          ? parsed
          : Array.isArray(parsed.items)
          ? parsed.items
          : parsed.symbol
          ? [parsed]
          : [];

        const validItems: PaperPlanProposalItem[] = rawItems
          .filter((item: any) => item && typeof item.symbol === 'string' && item.symbol.trim().length > 0)
          .map((item: any) => ({
            symbol: String(item.symbol).trim(),
            name: item.name ? String(item.name).trim() : undefined,
            account_mode: normalizeAccountMode(item.account_mode),
            strategy_id: item.strategy_id ? String(item.strategy_id).trim() : undefined,
            stop_loss_price:
              item.stop_loss_price !== undefined && item.stop_loss_price !== null && !Number.isNaN(Number(item.stop_loss_price))
                ? Number(item.stop_loss_price)
                : null,
            target_price:
              item.target_price !== undefined && item.target_price !== null && !Number.isNaN(Number(item.target_price))
                ? Number(item.target_price)
                : null,
            per_installment_amount:
              item.per_installment_amount !== undefined &&
              item.per_installment_amount !== null &&
              !Number.isNaN(Number(item.per_installment_amount))
                ? Number(item.per_installment_amount)
                : null,
            base_tranches:
              item.base_tranches !== undefined && item.base_tranches !== null && !Number.isNaN(Number(item.base_tranches))
                ? Number(item.base_tranches)
                : null,
            dca_interval_days:
              item.dca_interval_days !== undefined &&
              item.dca_interval_days !== null &&
              !Number.isNaN(Number(item.dca_interval_days))
                ? Number(item.dca_interval_days)
                : null,
            total_budget:
              item.total_budget !== undefined && item.total_budget !== null && !Number.isNaN(Number(item.total_budget))
                ? Number(item.total_budget)
                : null,
            reason: item.reason ? String(item.reason).trim() : undefined,
          }));

        if (validItems.length === 0) {
          return fullMatch;
        }

        paperProposals.push({
          title: typeof parsed.title === 'string' && parsed.title.trim() ? parsed.title.trim() : undefined,
          items: validItems,
        });
        return '';
      }

      if (tag === 'mirror_trade_proposal') {
        const rawItems = Array.isArray(parsed)
          ? parsed
          : Array.isArray(parsed.items)
          ? parsed.items
          : parsed.symbol
          ? [parsed]
          : [];

        const validItems: MirrorTradeProposalItem[] = rawItems
          .filter(
            (item: any) =>
              item &&
              typeof item.symbol === 'string' &&
              item.symbol.trim().length > 0 &&
              !Number.isNaN(Number(item.price)) &&
              Number(item.price) > 0 &&
              !Number.isNaN(Number(item.shares)) &&
              Number(item.shares) > 0
          )
          .map((item: any) => {
            const act = String(item.action || 'BUY').trim().toUpperCase();
            return {
              symbol: String(item.symbol).trim(),
              name: item.name ? String(item.name).trim() : undefined,
              action: act === 'SELL' ? 'SELL' : 'BUY',
              price: Number(item.price),
              shares: Math.max(1, Math.round(Number(item.shares))),
              account_mode: item.account_mode ? normalizeAccountMode(item.account_mode) : undefined,
              reason: item.reason ? String(item.reason).trim() : undefined,
            };
          });

        if (validItems.length === 0) {
          return fullMatch;
        }

        mirrorProposals.push({
          title: typeof parsed.title === 'string' && parsed.title.trim() ? parsed.title.trim() : undefined,
          items: validItems,
        });
        return '';
      }

      return fullMatch;
    })
    .replace(/\n{3,}/g, '\n\n')
    .trim();

  return { cleanContent, paperProposals, mirrorProposals };
}

type ItemActionState = {
  status: 'idle' | 'loading' | 'applied' | 'error';
  message?: string;
};

export interface ActionProposalCardsProps {
  paperProposals: PaperPlanProposal[];
  mirrorProposals: MirrorTradeProposal[];
  onApplied?: () => void;
}

export const ActionProposalCards: React.FC<ActionProposalCardsProps> = ({
  paperProposals,
  mirrorProposals,
  onApplied,
}) => {
  const [itemStates, setItemStates] = useState<Record<string, ItemActionState>>({});

  if (
    (!paperProposals || paperProposals.length === 0) &&
    (!mirrorProposals || mirrorProposals.length === 0)
  ) {
    return null;
  }

  const setItemState = (key: string, next: ItemActionState) => {
    setItemStates((prev) => ({ ...prev, [key]: next }));
  };

  const handleApplyPaperItem = async (key: string, item: PaperPlanProposalItem) => {
    const mode = normalizeAccountMode(item.account_mode);
    setItemState(key, { status: 'loading' });

    try {
      if (mode === 'ETF_DCA') {
        const baseTranches = Math.min(200, Math.max(2, Math.round(Number(item.base_tranches) || 20)));
        const rawPer =
          item.per_installment_amount && item.per_installment_amount > 0
            ? Number(item.per_installment_amount)
            : item.total_budget && item.total_budget > 0
            ? Math.round(Number(item.total_budget) / baseTranches)
            : 1500;
        const perInstallment = Math.max(100, Math.round(rawPer * 100) / 100);
        const totalBudget = Math.max(1000, Math.round(perInstallment * baseTranches * 100) / 100);
        const intervalDays = Math.min(30, Math.max(1, Math.round(Number(item.dca_interval_days) || 5)));

        await axios.post('/api/v1/etf-dca/plans', {
          symbol: item.symbol,
          name: item.name || undefined,
          strategy_id: item.strategy_id || 'ETF_WEEKLY_INFLECTION_DCA',
          per_installment_amount: perInstallment,
          base_tranches: baseTranches,
          total_budget: totalBudget,
          dca_interval_days: intervalDays,
          buy_initial_now: true,
        });
      } else {
        await axios.post('/api/v1/paper-center/manual-open', {
          symbol: item.symbol,
          name: item.name || undefined,
          account_mode: mode,
          strategy_id: item.strategy_id || undefined,
          stop_loss_price:
            item.stop_loss_price !== null && item.stop_loss_price !== undefined && item.stop_loss_price > 0
              ? Number(item.stop_loss_price)
              : undefined,
          target_price:
            item.target_price !== null && item.target_price !== undefined && item.target_price > 0
              ? Number(item.target_price)
              : undefined,
        });
      }

      setItemState(key, { status: 'applied', message: '已入账模拟盘' });
      onApplied?.();
    } catch (err: any) {
      setItemState(key, {
        status: 'error',
        message: formatAxiosError(err, '入账模拟盘失败，请重试'),
      });
    }
  };

  const handleApplyMirrorItem = async (key: string, item: MirrorTradeProposalItem) => {
    setItemState(key, { status: 'loading' });
    const actionUpper = String(item.action || 'BUY').trim().toUpperCase() === 'SELL' ? 'SELL' : 'BUY';

    try {
      await axios.post('/api/v1/paper-center/mirror-to-real', {
        symbol: item.symbol,
        name: item.name || undefined,
        action: actionUpper,
        price: Number(item.price),
        shares: Math.max(1, Math.round(Number(item.shares))),
        account_mode: item.account_mode ? normalizeAccountMode(item.account_mode) : 'MID_TERM',
        reason: item.reason || undefined,
      });

      setItemState(key, { status: 'applied', message: '已记入实盘' });
      onApplied?.();
    } catch (err: any) {
      setItemState(key, {
        status: 'error',
        message: formatAxiosError(err, '记入实盘交割失败，请重试'),
      });
    }
  };

  return (
    <div className="space-y-3 my-3 font-sans">
      {/* Paper Plan Proposals */}
      {paperProposals.map((proposal, pIdx) => (
        <div
          key={`paper-card-${pIdx}`}
          className="rounded-2xl bg-gradient-to-br from-slate-900 via-indigo-950/50 to-cyan-950/40 border border-cyan-500/35 p-4 shadow-xl space-y-3"
        >
          <div className="flex items-center justify-between gap-2 border-b border-cyan-900/50 pb-2.5">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="p-1.5 rounded-lg bg-cyan-950/90 text-cyan-300 border border-cyan-700/50 flex-shrink-0">
                <Layers className="w-4 h-4" />
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-bold text-sm text-white truncate">
                    {proposal.title || '首席总管 · 模拟盘建仓/定投提案'}
                  </span>
                  <span className="px-2 py-0.5 text-[10px] font-semibold rounded-full bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
                    共 {proposal.items.length} 项
                  </span>
                </div>
                <p className="text-[11px] text-slate-400">
                  支持一键写入四账本虚拟模拟盘（个股自动入账对应周期账本，ETF自动创建定投计划并建首笔底仓）
                </p>
              </div>
            </div>
            <Sparkles className="w-4 h-4 text-cyan-400/70 flex-shrink-0 hidden sm:block" />
          </div>

          <div className="space-y-2.5">
            {proposal.items.map((item, iIdx) => {
              const key = `paper-${pIdx}-${iIdx}-${item.symbol}`;
              const state = itemStates[key] || { status: 'idle' };
              const mode = normalizeAccountMode(item.account_mode);
              const modeMeta = getModeMeta(mode);

              const perAmount =
                item.per_installment_amount && item.per_installment_amount > 0
                  ? item.per_installment_amount
                  : item.total_budget && item.base_tranches
                  ? Math.round(item.total_budget / item.base_tranches)
                  : 1500;
              const tranches = item.base_tranches || 20;
              const intervalDays = item.dca_interval_days || 5;

              return (
                <div
                  key={key}
                  className="p-3 rounded-xl bg-slate-950/75 border border-slate-800/90 hover:border-cyan-500/40 transition-all space-y-2"
                >
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
                    <div className="space-y-1 min-w-0 flex-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span
                          className={`px-2 py-0.5 text-[11px] font-bold rounded-lg border ${modeMeta.badgeClass}`}
                        >
                          {modeMeta.badge}
                        </span>
                        <span className="font-bold text-sm text-slate-100">
                          {item.name || item.symbol}
                        </span>
                        <span className="px-1.5 py-0.5 text-[11px] font-mono font-semibold bg-slate-800/90 text-indigo-300 rounded">
                          {item.symbol}
                        </span>
                        {item.strategy_id && (
                          <span className="px-1.5 py-0.5 text-[10px] font-mono bg-slate-900 text-slate-400 border border-slate-800 rounded">
                            {item.strategy_id}
                          </span>
                        )}
                      </div>

                      {/* Key parameters */}
                      <div className="flex items-center gap-2 flex-wrap text-xs font-mono">
                        {mode === 'ETF_DCA' ? (
                          <>
                            <span className="px-2 py-0.5 rounded-md bg-cyan-950/70 text-cyan-200 border border-cyan-800/50">
                              每次¥{perAmount} × {tranches}份 / 每{intervalDays}日
                            </span>
                            <span className="text-[11px] text-slate-400">
                              总预算 ¥{(perAmount * tranches).toLocaleString()}
                            </span>
                          </>
                        ) : (
                          <>
                            {item.stop_loss_price != null && item.stop_loss_price > 0 && (
                              <span className="px-2 py-0.5 rounded-md bg-rose-950/70 text-rose-300 border border-rose-800/50">
                                止损 ¥{Number(item.stop_loss_price).toFixed(2)}
                              </span>
                            )}
                            {item.target_price != null && item.target_price > 0 && (
                              <span className="px-2 py-0.5 rounded-md bg-emerald-950/70 text-emerald-300 border border-emerald-800/50">
                                目标 ¥{Number(item.target_price).toFixed(2)}
                              </span>
                            )}
                            {(item.stop_loss_price == null || item.stop_loss_price <= 0) &&
                              (item.target_price == null || item.target_price <= 0) && (
                                <span className="text-[11px] text-slate-400 font-sans">
                                  按账本默认风控参数自动计算止损/止盈
                                </span>
                              )}
                          </>
                        )}
                      </div>

                      {item.reason && (
                        <p className="text-xs text-slate-300/90 leading-relaxed">{item.reason}</p>
                      )}
                    </div>

                    <div className="flex-shrink-0 flex items-center">
                      {state.status === 'applied' ? (
                        <span className="px-3 py-1.5 bg-emerald-950/90 text-emerald-300 border border-emerald-700/60 rounded-xl text-xs font-semibold flex items-center gap-1.5">
                          <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                          <span>已入账模拟盘</span>
                        </span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => handleApplyPaperItem(key, item)}
                          disabled={state.status === 'loading'}
                          className="px-3.5 py-1.5 bg-gradient-to-r from-cyan-600 to-indigo-600 hover:from-cyan-500 hover:to-indigo-500 disabled:opacity-60 text-white text-xs font-semibold rounded-xl shadow-md transition-all flex items-center gap-1.5 whitespace-nowrap"
                        >
                          {state.status === 'loading' ? (
                            <>
                              <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                              <span>入账中...</span>
                            </>
                          ) : (
                            <>
                              <Plus className="w-3.5 h-3.5" />
                              <span>一键入账模拟盘</span>
                            </>
                          )}
                        </button>
                      )}
                    </div>
                  </div>

                  {state.status === 'error' && state.message && (
                    <div className="flex items-center gap-1.5 text-[11px] text-rose-300 bg-rose-950/50 border border-rose-800/50 rounded-lg px-2.5 py-1.5">
                      <AlertTriangle className="w-3.5 h-3.5 text-rose-400 flex-shrink-0" />
                      <span>{state.message}</span>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ))}

      {/* Mirror Trade Proposals */}
      {mirrorProposals.map((proposal, mIdx) => (
        <div
          key={`mirror-card-${mIdx}`}
          className="rounded-2xl bg-gradient-to-br from-slate-900 via-emerald-950/40 to-amber-950/35 border border-emerald-500/35 p-4 shadow-xl space-y-3"
        >
          <div className="flex items-center justify-between gap-2 border-b border-emerald-900/50 pb-2.5">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="p-1.5 rounded-lg bg-emerald-950/90 text-emerald-300 border border-emerald-700/50 flex-shrink-0">
                <ArrowRightLeft className="w-4 h-4" />
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-bold text-sm text-white truncate">
                    {proposal.title || '首席总管 · 实盘交割镜像记账提案'}
                  </span>
                  <span className="px-2 py-0.5 text-[10px] font-semibold rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                    共 {proposal.items.length} 笔
                  </span>
                </div>
                <p className="text-[11px] text-slate-400">
                  确认您已在券商端完成真实成交后，可一键同步记入实盘交易交割流水（计划内执行）
                </p>
              </div>
            </div>
          </div>

          <div className="space-y-2.5">
            {proposal.items.map((item, iIdx) => {
              const key = `mirror-${mIdx}-${iIdx}-${item.symbol}-${item.action}`;
              const state = itemStates[key] || { status: 'idle' };
              const isSell = String(item.action || '').toUpperCase() === 'SELL';
              const modeMeta = item.account_mode ? getModeMeta(item.account_mode) : null;
              const estAmount = item.price * item.shares;

              return (
                <div
                  key={key}
                  className="p-3 rounded-xl bg-slate-950/75 border border-slate-800/90 hover:border-emerald-500/40 transition-all space-y-2"
                >
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
                    <div className="space-y-1 min-w-0 flex-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span
                          className={`px-2 py-0.5 text-[11px] font-bold rounded-lg border flex items-center gap-1 ${
                            isSell
                              ? 'bg-rose-950/90 text-rose-300 border-rose-700/60'
                              : 'bg-emerald-950/90 text-emerald-300 border-emerald-700/60'
                          }`}
                        >
                          {isSell ? (
                            <>
                              <TrendingDown className="w-3 h-3" />
                              <span>🔴 SELL</span>
                            </>
                          ) : (
                            <>
                              <TrendingUp className="w-3 h-3" />
                              <span>🟢 BUY</span>
                            </>
                          )}
                        </span>
                        <span className="font-bold text-sm text-slate-100">
                          {item.name || item.symbol}
                        </span>
                        <span className="px-1.5 py-0.5 text-[11px] font-mono font-semibold bg-slate-800/90 text-indigo-300 rounded">
                          {item.symbol}
                        </span>
                        {modeMeta && (
                          <span
                            className={`px-2 py-0.5 text-[10px] font-semibold rounded-md border ${modeMeta.badgeClass}`}
                          >
                            {modeMeta.badge}
                          </span>
                        )}
                      </div>

                      <div className="flex items-center gap-2.5 flex-wrap text-xs font-mono">
                        <span className="px-2 py-0.5 rounded-md bg-slate-900 text-amber-300 border border-slate-700/80">
                          ¥{Number(item.price).toFixed(item.price < 10 ? 3 : 2)} × {item.shares} 股
                        </span>
                        <span className="text-[11px] text-slate-400">
                          成交额约 ¥{estAmount.toLocaleString(undefined, { maximumFractionDigits: 2 })}
                        </span>
                      </div>

                      {item.reason && (
                        <p className="text-xs text-slate-300/90 leading-relaxed">{item.reason}</p>
                      )}
                    </div>

                    <div className="flex-shrink-0 flex items-center">
                      {state.status === 'applied' ? (
                        <span className="px-3 py-1.5 bg-emerald-950/90 text-emerald-300 border border-emerald-700/60 rounded-xl text-xs font-semibold flex items-center gap-1.5">
                          <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                          <span>已记入实盘</span>
                        </span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => handleApplyMirrorItem(key, item)}
                          disabled={state.status === 'loading'}
                          className="px-3.5 py-1.5 bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 disabled:opacity-60 text-white text-xs font-semibold rounded-xl shadow-md transition-all flex items-center gap-1.5 whitespace-nowrap"
                        >
                          {state.status === 'loading' ? (
                            <>
                              <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                              <span>记入中...</span>
                            </>
                          ) : (
                            <>
                              <CheckCircle2 className="w-3.5 h-3.5" />
                              <span>✅ 一键记入实盘交割</span>
                            </>
                          )}
                        </button>
                      )}
                    </div>
                  </div>

                  {state.status === 'error' && state.message && (
                    <div className="flex items-center gap-1.5 text-[11px] text-rose-300 bg-rose-950/50 border border-rose-800/50 rounded-lg px-2.5 py-1.5">
                      <AlertTriangle className="w-3.5 h-3.5 text-rose-400 flex-shrink-0" />
                      <span>{state.message}</span>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
};
