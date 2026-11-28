import React, { useState, useMemo, useEffect, useRef } from 'react';
import axios from 'axios';
import { Bell, CheckCircle2, ChevronDown, ChevronUp, ArrowRightLeft } from 'lucide-react';
import {
  ACCOUNT_META,
  ACCOUNT_MODE_ORDER,
  AccountMode,
  MirrorSignalItem,
  fmtMoney,
  normalizeAccountMode,
} from './types';

interface MirrorSignalBarProps {
  signals: MirrorSignalItem[];
  onSelectStock?: (symbol: string) => void;
  onMirrored?: (msg: string) => void;
}

export const MirrorSignalBar: React.FC<MirrorSignalBarProps> = ({
  signals,
  onSelectStock,
  onMirrored,
}) => {
  const [isExpanded, setIsExpanded] = useState<boolean>(signals.length > 0);
  const userToggledRef = useRef(false);
  const [mirroringKey, setMirroringKey] = useState<string | null>(null);
  const [mirroredKeys, setMirroredKeys] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (signals.length > 0 && !userToggledRef.current) {
      setIsExpanded(true);
    }
  }, [signals.length]);

  // Auto-expand when signals appear from 0 -> N
  const grouped = useMemo(() => {
    const map: Record<AccountMode, MirrorSignalItem[]> = {
      SHORT_TERM: [],
      MID_TERM: [],
      LONG_TERM: [],
      ETF_DCA: [],
    };
    for (const sig of signals) {
      const mode = normalizeAccountMode(sig.account_mode);
      map[mode].push(sig);
    }
    return map;
  }, [signals]);

  const getSignalKey = (sig: MirrorSignalItem, idx: number) =>
    `${sig.account_mode}-${sig.id ?? idx}-${sig.symbol}-${sig.action}`;

  const handleMirrorToReal = async (sig: MirrorSignalItem, key: string) => {
    setMirroringKey(key);
    try {
      const mode = normalizeAccountMode(sig.account_mode);
      const res = await axios.post('/api/v1/paper-center/mirror-to-real', {
        symbol: sig.symbol,
        name: sig.name,
        action: String(sig.action || 'BUY').toUpperCase().includes('SELL') ? 'SELL' : 'BUY',
        price: Number(sig.price || 0),
        shares: Math.max(1, Math.round(Number(sig.shares || 0))),
        account_mode: mode,
        reason: sig.reason || `模拟盘镜像(${ACCOUNT_META[mode].shortLabel})`,
      });
      setMirroredKeys((prev) => ({ ...prev, [key]: true }));
      onMirrored?.(
        res.data?.message ||
          `✅ 已将 ${sig.name}(${sig.symbol}) ${sig.action} 记入实盘交割单（计划内镜像）`
      );
    } catch (err: any) {
      alert('记入实盘交割失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setMirroringKey(null);
    }
  };

  if (signals.length === 0) {
    return (
      <div className="px-5 py-1.5 border-b border-slate-800/70 bg-slate-950/70 flex items-center justify-between text-[11px] text-slate-500 flex-shrink-0">
        <div className="flex items-center gap-2">
          <Bell className="w-3.5 h-3.5 text-slate-600" />
          <span>今日镜像跟单信号栏：暂无今日新增调仓信号（点击右上角「一键巡检四账户」实时核验触发）</span>
        </div>
      </div>
    );
  }

  return (
    <div className="border-b border-indigo-500/30 bg-gradient-to-r from-indigo-950/45 via-slate-900/90 to-emerald-950/35 flex-shrink-0">
      {/* Persistent Collapsible Header */}
      <button
        type="button"
        onClick={() => {
          userToggledRef.current = true;
          setIsExpanded((v) => !v);
        }}
        className="w-full px-5 py-2 flex flex-wrap items-center justify-between gap-2 text-left hover:bg-slate-900/40 transition-colors cursor-pointer"
      >
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-bold text-indigo-200">
            <ArrowRightLeft className="w-3.5 h-3.5 text-amber-400" />
            <span>今日模拟盘镜像跟单信号 ({signals.length})</span>
          </span>
          <div className="flex flex-wrap items-center gap-1.5">
            {ACCOUNT_MODE_ORDER.map((mode) => {
              const cnt = grouped[mode].length;
              if (cnt === 0) return null;
              const meta = ACCOUNT_META[mode];
              return (
                <span
                  key={mode}
                  className={`text-[10px] px-2 py-0.5 rounded-full border font-semibold ${meta.badgeClass}`}
                >
                  {meta.emoji} {meta.shortLabel} {cnt}
                </span>
              );
            })}
          </div>
        </div>
        <span className="flex items-center gap-1 text-[11px] text-slate-400">
          <span>{isExpanded ? '收起跟单栏' : '展开一键镜像实盘'}</span>
          {isExpanded ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
        </span>
      </button>

      {/* Expanded Signal Rows grouped by 4 modes */}
      {isExpanded && (
        <div className="px-5 pb-3 pt-1 max-h-48 overflow-y-auto space-y-2 border-t border-slate-800/60">
          {ACCOUNT_MODE_ORDER.map((mode) => {
            const list = grouped[mode];
            if (list.length === 0) return null;
            const meta = ACCOUNT_META[mode];
            return (
              <div key={mode} className="space-y-1">
                <div className="text-[10px] font-bold text-slate-400 flex items-center gap-1.5">
                  <span className={`px-1.5 py-0.2 rounded border ${meta.badgeClass}`}>
                    {meta.emoji} {meta.shortLabel}信号 ({list.length})
                  </span>
                </div>
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-1.5">
                  {list.map((sig, idx) => {
                    const key = getSignalKey(sig, idx);
                    const isMirrored = Boolean(mirroredKeys[key]);
                    const isBusy = mirroringKey === key;
                    const isSell = String(sig.action || '').toUpperCase().includes('SELL');
                    const amount = sig.amount ?? Number(sig.price || 0) * Number(sig.shares || 0);

                    return (
                      <div
                        key={key}
                        className="px-3 py-2 rounded-lg bg-slate-950/80 border border-slate-800 flex items-center justify-between gap-2 text-[11px]"
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span
                              className={`px-1.5 py-0.2 rounded text-[10px] font-bold ${
                                isSell
                                  ? 'bg-rose-500/20 text-rose-300 border border-rose-500/40'
                                  : 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                              }`}
                            >
                              {isSell ? '卖出' : '买入'}
                            </span>
                            <button
                              type="button"
                              onClick={() => onSelectStock?.(sig.symbol)}
                              className="font-bold text-slate-100 hover:text-indigo-300 cursor-pointer truncate"
                            >
                              {sig.name}
                            </button>
                            <span className="font-mono text-[10px] text-slate-400">{sig.symbol}</span>
                            <span className="font-mono text-[10px] text-slate-300">
                              ¥{Number(sig.price || 0).toFixed(2)} × {sig.shares}股
                            </span>
                            <span className="font-mono text-[10px] text-slate-500">
                              (¥{fmtMoney(amount, 0)})
                            </span>
                          </div>
                          {sig.reason && (
                            <div className="text-[10px] text-slate-400 truncate mt-0.5" title={sig.reason}>
                              {sig.reason}
                            </div>
                          )}
                        </div>

                        {isMirrored ? (
                          <span className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-500/15 border border-emerald-500/40 text-emerald-300 text-[10px] font-bold">
                            <CheckCircle2 className="w-3 h-3" /> 已记入
                          </span>
                        ) : (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleMirrorToReal(sig, key)}
                            className="shrink-0 px-2.5 py-1 rounded-lg bg-indigo-600/30 hover:bg-indigo-600 text-indigo-200 hover:text-white border border-indigo-500/40 text-[10px] font-bold cursor-pointer disabled:opacity-50 transition-colors"
                          >
                            {isBusy ? '记入中...' : '一键记入实盘交割'}
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
